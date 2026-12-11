"""Money on ERPNext: deposits as advances, inpatient final invoices with deposits applied, payer invoices,
refunds by cheque / M-Pesa B2C, returns (stock, services, partial), M-Pesa STK callbacks, WhatsApp approval
polls, auto and timeout approvals, cashier shifts, OPD drugs billed on dispense."""

import frappe
from frappe.utils import add_to_date, flt, now_datetime, nowdate

from hmis import compat
from hmis.engine import finance as F
from hmis.tests import fixtures as fx
from hmis.tests.test_inpatient import child_warehouse, ip_set, station, unit_type, ward

Base = compat.get_test_base()


def fin_set(**values):
	s = frappe.get_single("HMIS Finance Settings")
	s.update(values)
	s.flags.ignore_permissions = True
	s.save()
	frappe.clear_document_cache("HMIS Finance Settings", "HMIS Finance Settings")


def rule(request_type, approvers, **kw):
	for n in frappe.get_all("HMIS Approver Rule", filters={"request_type": request_type}, pluck="name"):
		frappe.delete_doc("HMIS Approver Rule", n, force=1, ignore_permissions=True)
	d = frappe.get_doc(dict({"doctype": "HMIS Approver Rule", "request_type": request_type, "min_amount": 0, "max_amount": 0, "company": fx.COMPANY,
		"enabled": 1, "approvers": [{"user": u} for u in approvers]}, **kw))
	d.insert(ignore_permissions=True)
	frappe.clear_document_cache("HMIS Approver Rule", d.name)
	return d.name


class TestFinance(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from hmis.ip.seed import seed_all

		fx.company()
		fx.holiday_list()
		seed_all()
		cls.dept = fx.department("HMIS Finance Medicine")
		cls.u_doc = fx.user(roles=("Physician",))
		cls.u_cash = fx.user(roles=("HMIS Billing",))
		cls.u_appr = fx.user(roles=("HMIS Billing",))
		import random

		cls.mobile = f"2547{random.randint(10000000, 99999999)}"
		frappe.db.set_value("User", cls.u_appr, "mobile_no", "+" + cls.mobile)
		cls.doc = fx.practitioner(cls.u_doc, cls.dept)
		fx.staff(cls.u_cash, "Other", [fx.COMPANY], [cls.dept])
		cls.rt = unit_type("HMIS Finance Ward")
		cls.beds = ward("HMIS Finance Ward", cls.rt, 3)
		cls.wh = child_warehouse("HMIS Finance Store")
		cls.st = station("HMIS Finance Station", cls.beds, cls.wh, cls.wh)
		fx.company_settings(opd_cash_warehouse=cls.wh, opd_insurance_warehouse=cls.wh, ipd_warehouse=cls.wh)
		cls.svc = fx.stock_item(fx.uid("SVC"))
		frappe.db.set_value("Item", cls.svc, "is_stock_item", 0)
		cls.drug = fx.stock_item(fx.uid("FDRUG"))
		fx.receive(cls.drug, 100, cls.wh, rate=10)
		for mop, kind in (("M-Pesa", "Phone"), ("Cheque", "Bank")):
			if not frappe.db.exists("Mode of Payment", mop):
				frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": mop, "type": kind, "enabled": 1}).insert(ignore_permissions=True)

	def setUp(self):
		frappe.set_user("Administrator")
		ip_set(money_gate_enabled=0, communication_dry_run=1, approval_by_otp=0, approval_by_sms=1, approval_by_email=0)
		fin_set(whatsapp_enabled=1, whatsapp_dry_run=1, mpesa_enabled=1, mpesa_dry_run=1, b2c_enabled=0, refund_approval_above=1000000,
			return_approval_required=0, return_window_days=30, require_open_shift=0, opd_drug_billing="On prescription", submit_ip_invoices=1)
		for b in self.beds:
			frappe.db.set_value("Healthcare Service Unit", b, {"hmis_bed_status": "Vacant Clean", "hmis_admission": None})

	def tearDown(self):
		frappe.set_user("Administrator")

	def _admit(self, bed=0):
		from hmis.ip import admission as A

		pat = fx.patient()
		v = fx.visit(pat, self.doc, self.dept)
		adm = A.request_admission(pat, "Malaria", visit=v, admitting_practitioner=self.doc, consultant=self.doc, medical_department=self.dept)
		A.reserve_bed(adm, self.beds[bed])
		A.receive_at_ward(adm, scan=adm)
		return frappe.get_doc("HMIS Admission", adm)

	def _lock(self, adm):
		from hmis.ip import discharge as D

		st = D.initiate(adm.name)
		ds = frappe.get_doc("HMIS Discharge Summary", st["summary"])
		for s in ds.sections:
			s.content = s.content or f"<p>{s.title}</p>"
		ds.save()
		D.sign_summary(ds.name)
		for c in st["clearances"]:
			if frappe.db.get_value("HMIS Discharge Clearance", c.name, "status") == "Pending":
				D.clear(c.name, "ok", waive=0 if c.mandatory else 1)
		return D.lock_bill(adm.name)

	# ------------------------------------------------------------------ inpatient
	def test_deposit_final_invoices_and_cheque_refund(self):
		from hmis.ip import billing as BL
		from hmis.ip import discharge as D

		adm = self._admit()
		dep = BL.collect_deposit(adm.name, 30000, "Cash", "RCPT-1")
		pe = frappe.db.get_value("HMIS Deposit", dep, "payment_entry")
		self.assertEqual(frappe.db.get_value("Payment Entry", pe, ["payment_type", "paid_amount", "unallocated_amount", "hmis_admission"]),
			("Receive", 30000, 30000, adm.name))
		BL.post_charge(adm, self.svc, 2, 4000, "Order", gated=False)
		insured = BL.post_charge(adm, self.svc, 1, 6000, "Order", gated=False)
		plan = fx.plan()
		frappe.db.set_value("HMIS IP Charge", insured, "payer_override", f"Insurer:{plan}")
		BL.recompute_charge(insured)
		out = self._lock(adm)
		adm.reload()
		si = frappe.get_doc("Sales Invoice", adm.patient_invoice)
		self.assertEqual((si.docstatus, si.grand_total, si.outstanding_amount, si.hmis_admission), (1, 8000, 0, adm.name))
		self.assertEqual(si.advances[0].reference_name, pe)
		payer_si = frappe.get_doc("Sales Invoice", adm.payer_invoices)
		self.assertEqual((payer_si.customer, payer_si.grand_total, payer_si.hmis_payer_role), (frappe.db.get_value("HMIS Payer Plan", plan, "payer"), 6000, "Payer"))
		self.assertEqual(out["balance_due"], 0)
		self.assertTrue(BL.refund_pending(adm.name))  # 22,000 left on the deposit
		self.assertRaises(frappe.ValidationError, D.issue_gate_pass, adm.name, 1)
		self.assertRaises(frappe.ValidationError, BL.raise_refund, adm.name, payout_method="Cheque")  # cheque needs its number
		r = BL.raise_refund(adm.name, payout_method="Cheque", cheque_no="000451", cheque_date=nowdate())
		ref = frappe.get_doc("HMIS Refund", r["refund"])
		self.assertEqual((ref.status, ref.amount, ref.mode_of_payment), ("Paid", 22000, "Cheque"))
		if ref.payment_entry:
			self.assertEqual(frappe.db.get_value("Payment Entry", ref.payment_entry, ["payment_type", "reference_no", "paid_amount"]), ("Pay", "000451", 22000))
		else:  # ERPNext v14 books the refund as a Journal Entry
			self.assertEqual(frappe.db.get_value("Journal Entry", ref.journal_entry, ["cheque_no", "total_debit"]), ("000451", 22000))
		self.assertFalse(BL.refund_pending(adm.name))
		D.scan_gate_pass(D.issue_gate_pass(adm.name, 1))

	def test_balance_by_mpesa_and_reversal_undoes_invoices(self):
		from hmis.finance import mpesa
		from hmis.ip import billing as BL
		from hmis.ip import discharge as D

		adm = self._admit(1)
		pr = mpesa.request_payment(adm.patient, 2000, "Deposit", phone="0712345678", admission=adm.name)  # dry run: confirmed at once
		self.assertEqual(frappe.db.get_value("HMIS Payment Request", pr, "status"), "Paid")
		self.assertEqual(BL.deposits_total(adm.name), 2000)
		BL.post_charge(adm, self.svc, 1, 5000, "Order", gated=False)
		self._lock(adm)
		adm.reload()
		self.assertEqual(frappe.db.get_value("Sales Invoice", adm.patient_invoice, "outstanding_amount"), 3000)
		self.assertRaises(frappe.ValidationError, D.issue_gate_pass, adm.name, 1)  # balance due
		mpesa.request_payment(adm.patient, 3000, "Invoice", phone="0712345678", sales_invoice=adm.patient_invoice)
		self.assertEqual(frappe.db.get_value("Sales Invoice", adm.patient_invoice, "outstanding_amount"), 0)
		inv = adm.patient_invoice
		rule("Reversal", [self.u_appr])
		req = BL.request_approval("Reversal", 0, "Readmit", adm.name)
		frappe.set_user(self.u_appr)
		BL.decide(req, 1)
		frappe.set_user("Administrator")
		D.reverse(adm.name, "Readmit", approval=req)
		adm.reload()
		self.assertFalse(adm.patient_invoice)
		cancelled = frappe.db.get_value("Sales Invoice", inv, "docstatus") == 2
		credited = frappe.db.exists("Sales Invoice", {"return_against": inv, "docstatus": 1})
		self.assertTrue(cancelled or credited)

	def test_stk_callback_is_idempotent_and_failure(self):
		from hmis.finance import mpesa

		adm = self._admit(2)
		pr = frappe.get_doc({"doctype": "HMIS Payment Request", "patient": adm.patient, "company": fx.COMPANY, "purpose": "Deposit", "amount": 1500,
			"phone": "254712345678", "admission": adm.name, "status": "Sent", "checkout_request_id": "ws_CO_TEST1"}).insert(ignore_permissions=True)
		body = {"Body": {"stkCallback": {"MerchantRequestID": "m", "CheckoutRequestID": "ws_CO_TEST1", "ResultCode": 0, "ResultDesc": "ok",
			"CallbackMetadata": {"Item": [{"Name": "Amount", "Value": 1500}, {"Name": "MpesaReceiptNumber", "Value": "SLK1"}, {"Name": "PhoneNumber", "Value": 254712345678}]}}}}
		self.assertEqual(mpesa.process_stk(body), "Paid")
		self.assertEqual(mpesa.process_stk(body), "Paid")  # replay
		self.assertEqual(frappe.db.count("HMIS Deposit", {"payment_request": pr.name}), 1)
		self.assertEqual(frappe.db.get_value("HMIS Deposit", {"payment_request": pr.name}, "reference_no"), "SLK1")
		pr2 = frappe.get_doc({"doctype": "HMIS Payment Request", "patient": adm.patient, "company": fx.COMPANY, "purpose": "Deposit", "amount": 100,
			"phone": "254712345678", "admission": adm.name, "status": "Sent", "checkout_request_id": "ws_CO_TEST2"}).insert(ignore_permissions=True)
		mpesa.process_stk({"Body": {"stkCallback": {"CheckoutRequestID": "ws_CO_TEST2", "ResultCode": 1032, "ResultDesc": "Cancelled by user"}}})
		self.assertEqual(frappe.db.get_value("HMIS Payment Request", pr2.name, "status"), "Cancelled")

	# ------------------------------------------------------------------ approvals
	def test_whatsapp_poll_partial_approval_of_refund(self):
		from hmis.finance import common as C
		from hmis.finance import whatsapp

		fin_set(refund_approval_above=0)
		rule("Refund", [self.u_appr], whatsapp_poll=1, options=[{"label": "Approve", "action": "Approve"}, {"label": "Reject", "action": "Reject"},
			{"label": "Approve 50%", "action": "Approve Partial", "percent": 50}])
		pat = fx.patient()
		C.receive(fx.COMPANY, C.customer_for(pat), 4000, "Cash")
		r = frappe.get_doc({"doctype": "HMIS Refund", "patient": pat, "company": fx.COMPANY, "source": "Overpayment", "amount": 4000, "reason": "Paid twice",
			"payout_method": "Cash"}).insert(ignore_permissions=True)
		r.submit()
		r.reload()
		self.assertEqual(r.status, "Awaiting Approval")
		log = frappe.get_all("HMIS Communication Log", filters={"reference_name": r.approval, "channel": "WhatsApp"}, pluck="message")
		self.assertTrue(log and "Approve 50%" in log[0])
		stranger = F.InboundMessage("254799999999", "w1", reply_id=F.reply_id(C.site_secret(), r.approval, 2))
		self.assertIsNone(whatsapp.handle(stranger))  # not the approver's phone
		forged = F.InboundMessage(self.mobile, "w2", reply_id=F.reply_id("wrong-secret", r.approval, 0))
		self.assertIsNone(whatsapp.handle(forged))
		self.assertEqual(frappe.db.get_value("HMIS Approval Request", r.approval, "status"), "Pending")
		ok = F.InboundMessage(self.mobile, "w3", reply_id=F.reply_id(C.site_secret(), r.approval, 2), reply_title="Approve 50%")
		self.assertEqual(whatsapp.handle(ok), "Approved")
		r.reload()
		req = frappe.get_doc("HMIS Approval Request", r.approval)
		self.assertEqual((req.decision_channel, req.approved_amount, req.decided_by), ("WhatsApp", 2000, self.u_appr))
		self.assertEqual((r.status, r.amount), ("Paid", 2000))

	def test_typed_reply_auto_rule_and_timeouts(self):
		from hmis.finance import approvals
		from hmis.finance import common as C
		from hmis.finance import whatsapp

		fin_set(refund_approval_above=0)
		rule("Refund", [self.u_appr], auto_approve_below=500, whatsapp_poll=1)
		pat = fx.patient()
		C.receive(fx.COMPANY, C.customer_for(pat), 3000, "Cash")
		small = frappe.get_doc({"doctype": "HMIS Refund", "patient": pat, "company": fx.COMPANY, "source": "Overpayment", "amount": 300, "reason": "Change",
			"payout_method": "Cash"}).insert(ignore_permissions=True)
		small.submit()
		small.reload()
		self.assertEqual((small.status, frappe.db.get_value("HMIS Approval Request", small.approval, "decision_channel")), ("Paid", "Auto Rule"))
		big = frappe.get_doc({"doctype": "HMIS Refund", "patient": pat, "company": fx.COMPANY, "source": "Overpayment", "amount": 1000, "reason": "Change",
			"payout_method": "Cash"}).insert(ignore_permissions=True)
		big.submit()
		big.reload()
		self.assertEqual(whatsapp.handle(F.InboundMessage("0" + self.mobile[3:], "t1", text=f"{big.approval} reject")), "Rejected")
		big.reload()
		self.assertEqual(big.status, "Cancelled")

		rule("Credit Limit", [self.u_appr], timeout_minutes=30, on_timeout="Escalate", escalate_to=[{"user": self.u_cash}])
		req = approvals.request("Credit Limit", 5000, "Long stay", company=fx.COMPANY)
		frappe.db.set_value("HMIS Approval Request", req.name, "creation", add_to_date(now_datetime(), minutes=-31), update_modified=False)
		approvals.process_timeouts()
		req.reload()
		self.assertEqual((req.status, req.escalated), ("Pending", 1))
		self.assertIn(self.u_cash, req.approvers)
		rule("Discount", [self.u_appr], timeout_minutes=10, on_timeout="Reject")
		req2 = approvals.request("Discount", 100, "Goodwill", company=fx.COMPANY)
		frappe.db.set_value("HMIS Approval Request", req2.name, "creation", add_to_date(now_datetime(), minutes=-11), update_modified=False)
		approvals.process_timeouts()
		self.assertEqual(frappe.db.get_value("HMIS Approval Request", req2.name, ["status", "decision_channel"]), ("Rejected", "Timeout"))

	# ------------------------------------------------------------------ returns
	def _paid_bill(self, lines):
		from hmis.finance import common as C

		pat = fx.patient()
		si = frappe.new_doc("Sales Invoice")
		si.update({"customer": C.customer_for(pat), "company": fx.COMPANY, "due_date": nowdate(), "hmis_patient": pat, "hmis_payer_role": "Patient"})
		for item, qty, rate in lines:
			si.append("items", {"item_code": item, "qty": qty, "rate": rate})
		si.set_missing_values()
		for row, (_i, _q, rate) in zip(si.items, lines):
			row.rate = rate
		si.insert(ignore_permissions=True)
		C.pay_invoice(si.name, "Cash")
		return pat, si.name

	def test_partial_returns_stock_services_and_refunds(self):
		from hmis.hmis_finance.doctype.hmis_return.hmis_return import get_return_lines
		from hmis.ops.dispense import bin_qty

		physio = fx.stock_item(fx.uid("PHYSIO"))
		frappe.db.set_value("Item", physio, "is_stock_item", 0)
		proc = fx.stock_item(fx.uid("PROC"))
		frappe.db.set_value("Item", proc, "is_stock_item", 0)
		pat, si = self._paid_bill([(self.drug, 10, 25), (physio, 5, 2000), (proc, 1, 10000)])
		lines = {x["item_code"]: x for x in get_return_lines(si)}
		before = bin_qty(self.drug, self.wh)
		ret = frappe.get_doc({"doctype": "HMIS Return", "sales_invoice": si, "reason": "Stopped treatment", "refund_now": 1, "payout_method": "Cash",
			"items": [{"invoice_item": lines[self.drug]["invoice_item"], "item_code": self.drug, "qty": 4, "warehouse": self.wh},
				{"invoice_item": lines[physio]["invoice_item"], "item_code": physio, "qty": 2}]}).insert(ignore_permissions=True)
		self.assertEqual((ret.total_amount, ret.return_kind), (4100, "Items and Services"))
		ret.submit()
		ret.reload()
		self.assertEqual(ret.status, "Completed")
		cn = frappe.get_doc("Sales Invoice", ret.credit_note)
		self.assertEqual((cn.is_return, cn.return_against, cn.grand_total), (1, si, -4100))
		self.assertEqual(bin_qty(self.drug, self.wh), before + 4)
		self.assertEqual(frappe.db.get_value("HMIS Refund", ret.refund, ["status", "amount", "source"]), ("Paid", 4100, "Credit Note"))
		self.assertEqual(get_return_lines(si)[0]["already_returned_qty"], 4)
		over = frappe.get_doc({"doctype": "HMIS Return", "sales_invoice": si, "reason": "x", "refund_now": 0,
			"items": [{"invoice_item": lines[self.drug]["invoice_item"], "item_code": self.drug, "qty": 7}]})
		self.assertRaises(frappe.ValidationError, over.insert, ignore_permissions=True)  # only 6 left

		fin_set(b2c_enabled=1)
		part = frappe.get_doc({"doctype": "HMIS Return", "sales_invoice": si, "reason": "Procedure stopped half way", "refund_now": 1, "payout_method": "M-Pesa",
			"phone": "0712345678", "items": [{"invoice_item": lines[proc]["invoice_item"], "item_code": proc, "amount": 4000}]}).insert(ignore_permissions=True)
		part.submit()
		part.reload()
		self.assertEqual(frappe.db.get_value("Sales Invoice", part.credit_note, "grand_total"), -4000)
		r = frappe.get_doc("HMIS Refund", part.refund)
		self.assertEqual((r.status, r.payout_method, r.mpesa_receipt.startswith("DRYB2C")), ("Paid", "M-Pesa", True))
		again = frappe.get_doc({"doctype": "HMIS Return", "sales_invoice": si, "reason": "x", "refund_now": 0,
			"items": [{"invoice_item": lines[proc]["invoice_item"], "item_code": proc, "amount": 6500}]})
		self.assertRaises(frappe.ValidationError, again.insert, ignore_permissions=True)  # only 6,000 left

	def test_return_needs_approval_and_rejection(self):
		fin_set(return_approval_required=1, return_approval_above=100)
		rule("Return", [self.u_appr])
		pat, si = self._paid_bill([(self.drug, 4, 25)])
		row = frappe.db.get_value("Sales Invoice Item", {"parent": si}, "name")
		ret = frappe.get_doc({"doctype": "HMIS Return", "sales_invoice": si, "reason": "Allergy", "refund_now": 1, "payout_method": "Cash",
			"items": [{"invoice_item": row, "item_code": self.drug, "qty": 2, "warehouse": self.wh}]}).insert(ignore_permissions=True)
		self.assertEqual(ret.total_amount, 50)
		ret.submit()  # below 100: no approval
		self.assertEqual(frappe.db.get_value("HMIS Return", ret.name, "status"), "Completed")
		ret2 = frappe.get_doc({"doctype": "HMIS Return", "sales_invoice": si, "reason": "Allergy", "refund_now": 0,
			"items": [{"invoice_item": row, "item_code": self.drug, "qty": 2, "warehouse": self.wh}]}).insert(ignore_permissions=True)
		fin_set(return_approval_above=10)
		ret2.reload()
		ret2.submit()
		ret2.reload()
		self.assertEqual(ret2.status, "Awaiting Approval")
		from hmis.finance import approvals

		frappe.set_user(self.u_appr)
		approvals.decide(ret2.approval, 0, note="Not ours")
		frappe.set_user("Administrator")
		ret2.reload()
		self.assertEqual((ret2.status, ret2.credit_note), ("Cancelled", None))

	# ------------------------------------------------------------------ cashier and pharmacy
	def test_cashier_shift(self):
		from hmis.finance import cashier
		from hmis.finance import common as C

		fin_set(require_open_shift=1)
		frappe.set_user(self.u_cash)
		pat = fx.patient()
		frappe.set_user("Administrator")
		inv = frappe.new_doc("Sales Invoice")
		inv.update({"customer": C.customer_for(pat), "company": fx.COMPANY, "due_date": nowdate(), "hmis_patient": pat, "hmis_payer_role": "Patient"})
		inv.append("items", {"item_code": self.svc, "qty": 1, "rate": 2500})
		inv.set_missing_values()
		inv.items[0].rate = 2500
		inv.insert(ignore_permissions=True)
		inv.submit()
		frappe.set_user(self.u_cash)
		self.assertRaises(frappe.ValidationError, cashier.collect, inv.name, "Cash")  # no open shift
		shift = cashier.open_shift(fx.COMPANY, 1000)
		pe = cashier.collect(inv.name, "Cash", reference_no="R1")
		self.assertEqual(frappe.db.get_value("Payment Entry", pe, ["hmis_cashier_shift", "hmis_cashier"]), (shift, self.u_cash))
		res = cashier.close_shift(shift, 3400)
		frappe.set_user("Administrator")
		self.assertEqual((res["expected_cash"], res["difference"]), (3500, -100))
		self.assertEqual(frappe.db.get_value("HMIS Cashier Shift", shift, "status"), "Closed")

	def test_opd_drugs_billed_on_dispense(self):
		from hmis.api import opd

		fin_set(opd_drug_billing="On dispense")
		fx.settings_set(require_icd11_on_submit=0, credential_check=0, auto_create_dispense=1, allow_partial_dispense=1, min_shelf_days=0)
		pl = frappe.db.get_single_value("Selling Settings", "selling_price_list") or frappe.db.get_value("Price List", {"selling": 1, "enabled": 1})
		for item, rate in ((self.drug, 30), (self.svc, 1000)):
			if not frappe.db.exists("Item Price", {"item_code": item, "price_list": pl}):
				frappe.get_doc({"doctype": "Item Price", "item_code": item, "price_list": pl, "price_list_rate": rate}).insert(ignore_permissions=True)
		pat = fx.patient()
		v = fx.visit(pat, self.doc, self.dept, status="Ready for Consultation")
		enc = fx.encounter(pat, self.doc, self.dept, hmis_visit=v)
		enc.append("drug_prescription", fx.drug_row(self.drug, qty=6))
		enc.save(ignore_permissions=True)
		enc.submit()
		self.assertRaises(frappe.ValidationError, opd.bill_visit, v)  # only drugs: nothing on the visit bill
		d = frappe.get_doc("HMIS Dispense", {"encounter": enc.name})
		d.items[0].qty = 4
		d.save()
		d.submit()
		si = frappe.get_all("Sales Invoice", filters={"remarks": f"Pharmacy {d.name}"}, fields=["name", "grand_total"])
		self.assertEqual(len(si), 1)
		self.assertEqual(frappe.db.get_value("Sales Invoice Item", {"parent": si[0].name}, "qty"), 4)
		self.assertEqual(flt(si[0].grand_total), 120)
