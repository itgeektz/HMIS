# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, getdate, nowdate

from hmis.engine import finance as F


class HMISReturn(Document):
	"""Returns move goods or services back: items go back to stock, services are credited, in full or in part
	(a quantity, or part of a service line's value). A credit note is made; the money is refunded now or left on
	the patient's account. Refunds without a return are HMIS Refund."""

	def validate(self):
		from hmis.finance import common as C

		si = frappe.get_doc("Sales Invoice", self.sales_invoice)
		if si.docstatus != 1 or cint(si.is_return):
			frappe.throw(_("Choose a submitted sales invoice (not a credit note)"))
		self.patient = si.get("hmis_patient") or si.get("patient")
		if not self.patient:
			frappe.throw(_("{0} is not a patient invoice").format(si.name))
		self.company, self.visit, self.admission = si.company, si.get("hmis_visit"), si.get("hmis_admission")
		days = cint(C.settings().return_window_days)
		if days and getdate(si.posting_date) < getdate(add_days(nowdate(), -days)):
			frappe.throw(_("Returns are accepted within {0} days of the bill").format(days))
		rows = {r.name: r for r in si.items}
		done = returned_so_far(self.sales_invoice, exclude=self.name)
		lines = []
		for ln in self.items:
			src = rows.get(ln.invoice_item) or next((r for r in si.items if r.item_code == ln.item_code), None)
			if not src:
				frappe.throw(_("{0} is not on invoice {1}").format(ln.item_code, si.name))
			ln.invoice_item, ln.item_name, ln.invoiced_qty, ln.rate = src.name, src.item_name, flt(src.qty), flt(src.net_rate or src.rate)
			ln.is_stock = cint(frappe.db.get_value("Item", src.item_code, "is_stock_item"))
			ln.already_returned_qty = done.get(src.name, (0, 0))[0]
			if ln.is_stock and flt(ln.qty) and not ln.warehouse:
				ln.warehouse = self._warehouse_for(ln.item_code)
			lines.append(F.ReturnLine(src.name, ln.item_code, ln.invoiced_qty, ln.rate, ln.already_returned_qty, done.get(src.name, (0, 0))[1],
				flt(ln.qty), flt(ln.amount), bool(ln.is_stock)))
			ln.return_value = float(F.money(ln.amount) if flt(ln.amount) else F.money(flt(ln.qty) * ln.rate))
		self.items = [ln for ln in self.items if flt(ln.qty) or flt(ln.amount)]
		self.total_amount = float(C.guard(F.check_return, lines))
		kinds = {bool(ln.is_stock) for ln in self.items}
		self.return_kind = "Items and Services" if len(kinds) == 2 else ("Items" if True in kinds else "Services")
		if any(flt(ln.amount) and not ln.is_stock for ln in self.items) and flt(si.outstanding_amount) > 0.005:
			frappe.throw(_("Part of a service's value can be returned only on a paid bill; for an unpaid bill give a discount instead"))
		if cint(self.refund_now):
			if si.get("hmis_payer_role") == "Payer":
				frappe.throw(_("Money for an insurer's invoice goes back through the claim; untick Refund the Money Now"))
			C.guard(F.check_payout, self.payout_method, cheque_no=self.cheque_no, cheque_date=self.cheque_date, bank_reference=self.bank_reference,
				phone=self.phone)

	def _warehouse_for(self, item_code):
		from hmis.finance import common as C

		if self.visit:
			wh = frappe.db.sql("""select d.warehouse from `tabHMIS Dispense` d join `tabHMIS Dispense Item` i on i.parent=d.name
				where d.visit=%s and d.docstatus=1 and i.item_code=%s order by d.creation desc limit 1""", (self.visit, item_code))
			if wh:
				return wh[0][0]
		return C.settings().restock_warehouse or frappe.db.get_value("HMIS Company Settings", self.company, "opd_cash_warehouse")

	def needs_approval(self):
		from hmis.finance import common as C

		s = C.settings()
		return cint(s.return_approval_required) and flt(self.total_amount) > flt(s.return_approval_above)

	def on_submit(self):
		from hmis.finance import approvals

		if self.needs_approval():
			self.db_set("status", "Awaiting Approval")
			req = approvals.request("Return", self.total_amount, self.reason, company=self.company, patient=self.patient, admission=self.admission,
				reference=("HMIS Return", self.name))
			self.db_set("approval", req.name)
			return
		self.complete()

	def on_approval(self, req):
		self.reload()
		if self.docstatus != 1 or self.status != "Awaiting Approval":
			return
		if req.status == "Approved":
			self.complete()
		else:
			self.db_set("status", "Cancelled")
			self.add_comment("Info", _("Return rejected ({0})").format(req.name))

	def complete(self):
		from hmis.finance import common as C

		cn = C.as_system(self._credit_note)
		self.db_set({"credit_note": cn, "status": "Approved"})
		se = C.as_system(self._restock)
		if se:
			self.db_set("stock_entry", se)
		if cint(self.refund_now):
			refundable = round(-flt(frappe.db.get_value("Sales Invoice", cn, "outstanding_amount")), 2)
			if refundable <= 0:  # the bill was not paid: the credit note reduced what is owed instead
				refundable = round(min(flt(self.total_amount), C.customer_credit(C.customer_for(self.patient), self.company)), 2)
			if refundable > 0:
				r = frappe.get_doc({"doctype": "HMIS Refund", "patient": self.patient, "company": self.company, "source": "Credit Note", "credit_note": cn,
					"visit": self.visit, "admission": self.admission, "amount": min(refundable, flt(self.total_amount)), "reason": self.reason,
					"payout_method": self.payout_method, "mode_of_payment": self.mode_of_payment, "cheque_no": self.cheque_no, "cheque_date": self.cheque_date,
					"bank_reference": self.bank_reference, "phone": self.phone, "return_doc": self.name})
				r.flags.approved_upstream = True  # the return itself was approved (or below the limit)
				r.insert(ignore_permissions=True)
				r.submit()
				self.db_set("refund", r.name)
		self.db_set("status", "Completed")

	def _credit_note(self):
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		partial_value = any(flt(ln.amount) and not ln.is_stock for ln in self.items)
		src = frappe.get_doc("Sales Invoice", self.sales_invoice)
		if partial_value:
			# part of a line's value: a credit note at the returned value (the bill was paid; tracked against it by this return)
			cn = frappe.new_doc("Sales Invoice")
			cn.update({"customer": src.customer, "company": src.company, "is_return": 1, "posting_date": nowdate(), "due_date": nowdate(),
				"selling_price_list": src.selling_price_list, "currency": src.currency, "debit_to": src.debit_to})
			for f in ("hmis_patient", "hmis_visit", "hmis_admission", "hmis_payer_role", "patient"):
				if cn.meta.has_field(f):
					cn.set(f, src.get(f))
			rows = {r.name: r for r in src.items}
			for ln in self.items:
				r = rows[ln.invoice_item]
				qty = flt(ln.qty) or 1
				cn.append("items", {"item_code": ln.item_code, "qty": -qty, "rate": flt(ln.return_value) / qty, "income_account": r.income_account,
					"cost_center": r.cost_center, "uom": r.uom, "conversion_factor": r.conversion_factor})
			cn.set_missing_values()
			for row, ln in zip(cn.items, self.items):
				qty = flt(ln.qty) or 1
				row.rate = flt(ln.return_value) / qty
				row.price_list_rate = row.rate
				row.discount_percentage = 0
		else:
			cn = make_return_doc("Sales Invoice", self.sales_invoice)
			want = {ln.invoice_item: ln for ln in self.items}
			cn.items = [row for row in cn.items if row.get("sales_invoice_item") in want]
			for row in cn.items:
				row.qty = -flt(want[row.sales_invoice_item].qty)
				row.stock_qty = row.qty * flt(row.conversion_factor or 1)
			if cn.meta.has_field("update_outstanding_for_self"):
				cn.update_outstanding_for_self = 1 if flt(src.outstanding_amount) <= 0.005 else 0
			cn.update_stock = 0  # stock comes back through the restock entry
		cn.remarks = _("Return {0}: {1}").format(self.name, self.reason)
		cn.flags.hmis_payer_checked = True
		cn.calculate_taxes_and_totals()
		cn.insert(ignore_permissions=True)
		cn.submit()
		return cn.name

	def _restock(self):
		"""Items back on the shelf: through the original dispense when there is one, else a receipt into the warehouse."""
		stock = [ln for ln in self.items if ln.is_stock and flt(ln.qty)]
		if not stock:
			return None
		if self.visit:
			disp = frappe.db.get_value("HMIS Dispense", {"visit": self.visit, "docstatus": 1, "status": ("in", ["Dispensed", "Partly Dispensed", "Returned"])}, "name")
			if disp:
				from hmis.ops.dispense import make_return

				try:
					make_return(disp, [{"item_code": ln.item_code, "qty": flt(ln.qty)} for ln in stock])
					return frappe.db.get_value("HMIS Dispense", disp, "return_stock_entry")
				except frappe.ValidationError:
					frappe.clear_messages()
		se = frappe.new_doc("Stock Entry")
		se.update({"stock_entry_type": "Material Receipt", "purpose": "Material Receipt", "company": self.company,
			"remarks": _("Return {0} from {1}").format(self.name, self.patient)})
		for ln in stock:
			rate = flt(frappe.db.get_value("Bin", {"item_code": ln.item_code, "warehouse": ln.warehouse}, "valuation_rate")) or flt(
				frappe.db.get_value("Item", ln.item_code, "valuation_rate"))
			se.append("items", {"item_code": ln.item_code, "qty": flt(ln.qty), "t_warehouse": ln.warehouse, "basic_rate": rate, "batch_no": ln.batch_no,
				"allow_zero_valuation_rate": 0 if rate else 1})
		se.insert(ignore_permissions=True)
		se.submit()
		return se.name

	def on_cancel(self):
		if self.status == "Completed":
			frappe.throw(_("A completed return is reversed by billing again, not by cancelling it"))
		self.db_set("status", "Cancelled")
		if self.approval and frappe.db.get_value("HMIS Approval Request", self.approval, "status") == "Pending":
			frappe.db.set_value("HMIS Approval Request", self.approval, "status", "Cancelled")


def returned_so_far(sales_invoice, exclude=None):
	"""{invoice row: (qty returned, value returned)} from submitted returns that went through."""
	out = {}
	rows = frappe.db.sql("""select l.invoice_item, l.qty, l.return_value from `tabHMIS Return Line` l join `tabHMIS Return` r on r.name=l.parent
		where r.sales_invoice=%s and r.docstatus=1 and r.status in ('Awaiting Approval', 'Approved', 'Completed') and r.name!=%s""",
		(sales_invoice, exclude or ""), as_dict=True)
	for r in rows:
		q, v = out.get(r.invoice_item, (0, 0))
		out[r.invoice_item] = (q + flt(r.qty), v + flt(r.return_value))
	return out


@frappe.whitelist()
def get_return_lines(sales_invoice):
	"""Invoice lines with what is left to return, to fill the return form."""
	si = frappe.get_doc("Sales Invoice", sales_invoice)
	si.check_permission("read")
	done = returned_so_far(sales_invoice)
	out = []
	for r in si.items:
		q, v = done.get(r.name, (0, 0))
		out.append({"invoice_item": r.name, "item_code": r.item_code, "item_name": r.item_name, "is_stock": cint(frappe.db.get_value("Item", r.item_code, "is_stock_item")),
			"invoiced_qty": flt(r.qty), "already_returned_qty": q, "rate": flt(r.net_rate or r.rate), "left_value": round(flt(r.amount) - v, 2)})
	return out
